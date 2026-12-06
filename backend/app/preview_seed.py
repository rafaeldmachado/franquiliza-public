"""Synthetic PR data with real OIDC identity. Refuses production or demo auth."""

import argparse
import json
import os
from datetime import date, timedelta
from pathlib import Path
from .db import Session, Tenant, Store, Membership, Record

if (
    os.environ.get("FQ_ENV") != "preview"
    or os.environ.get("ALLOW_DEMO_AUTH") != "false"
):
    raise RuntimeError("Preview seed is forbidden outside an authenticated preview")
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--smoke-fixture", action="store_true")
args = parser.parse_args()
subject = os.environ["PREVIEW_OWNER_SUBJECT"]
with Session.begin() as db:
    if not db.get(Tenant, "preview"):
        db.add(Tenant(id="preview", name="Negócio de teste"))
        db.flush()
        db.add(
            Store(
                id="preview-store",
                tenant_id="preview",
                name="Loja de teste",
                slug="loja-teste",
                settings={
                    "address": "Endereço de demonstração",
                    "hours": "Segunda a sexta, 9h às 18h",
                },
            )
        )
        db.flush()
        for i in range(14):
            db.add(
                Record(
                    tenant_id="preview",
                    store_id="preview-store",
                    kind="sale",
                    source_id=f"preview-{i}",
                    data={
                        "date": str(date.today() - timedelta(days=i)),
                        "seller": subject,
                        "net": 100 + i * 23,
                        "units": 2,
                        "customer": "synthetic",
                    },
                )
            )
        db.add(
            Record(
                tenant_id="preview",
                store_id="preview-store",
                kind="product",
                source_id="preview-product",
                data={
                    "name": "Produto de teste",
                    "category": "Demonstração",
                    "price": 99.9,
                    "stock": 10,
                    "published": True,
                    "description": "Produto fictício para validar a vitrine.",
                    "variants": ["P", "M", "G"],
                },
            )
        )
    member = (
        db.query(Membership)
        .filter_by(subject=subject, tenant_id="preview", store_id="preview-store")
        .first()
    )
    if not member:
        db.add(
            Membership(
                subject=subject,
                name="Responsável pelo preview",
                tenant_id="preview",
                store_id="preview-store",
                role="owner",
            )
        )
    from .bi.fixtures import seed as seed_bi

    if args.smoke_fixture:
        fixture_path = (
            Path(__file__).resolve().parents[1] / "fixtures" / "ci-bi-smoke.json"
        )
        seed_bi(
            db,
            "preview",
            "preview-store",
            subject,
            evidence=False,
            fixture=json.loads(fixture_path.read_text()),
        )
    else:
        seed_bi(db, "preview", "preview-store", subject)
fixture_description = "synthetic BI" if args.smoke_fixture else "masked Grafana BI"
print(f"Preview fixtures ready ({fixture_description})")
