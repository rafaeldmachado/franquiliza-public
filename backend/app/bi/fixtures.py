"""Frozen, masked Grafana facts for preview and isolated tests; never a live fallback."""

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
import gzip
import json
import os
from pathlib import Path

from sqlalchemy import select

from ..db import Connection, Record, Store, engine
from ..erp_models import FinanceEntry, PaymentComponent, SyncStream
from ..integrations.mapping import stable_id, parse_date
from ..integrations.storage import persist_page
from ..integrations.varejonline import resource_for

DIRECTORY = Path(__file__).resolve().parents[2] / "fixtures" / "grafana"


def read_fixture():
    path = DIRECTORY / "retail-masked.json.gz"
    if not path.exists():
        raise FileNotFoundError(
            "Private Grafana fixtures are omitted from this public snapshot"
        )
    with gzip.open(path, "rt") as source:
        return json.load(source, parse_float=Decimal)


def clean(value):
    # The legacy PostgreSQL datasource stored IEEE floats. Canonical money has
    # eight decimal places; quantize the binary tails at this import boundary.
    if isinstance(value, Decimal):
        return str(value.quantize(Decimal("0.00000001")))
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items()}
    if isinstance(value, list):
        return [clean(item) for item in value]
    return value


def seed(db, tenant, store, subject, *, evidence=True, fixture=None):
    permitted = (
        os.getenv("FQ_ENV") == "preview" and os.getenv("ALLOW_DEMO_AUTH") == "false"
    ) or str(engine.url.database).endswith("_test")
    if not permitted:
        raise RuntimeError(
            "Grafana fixtures require an authenticated preview or an isolated test database"
        )
    key = f"grafana-fixture-{store}"
    if existing := db.get(Connection, key):
        from .fixture_evidence import seed_evidence

        if evidence:
            seed_evidence(db, existing, read_fixture())
        return key
    if fixture is None:
        fixture = read_fixture()
    manifest, data = fixture["manifest"], fixture["resources"]
    captured = datetime.fromisoformat(manifest["captured_at"])
    connection = Connection(
        id=key,
        tenant_id=tenant,
        store_id=store,
        provider="varejonline",
        branch_id="1",
        status="fixture",
        paused=True,
        config={
            "source": {
                "branch_name": manifest.get("source_name", "Grafana · base de validação")
            },
            "fixture": {
                "start": manifest["start"],
                "end": manifest["end"],
                "as_of": manifest["captured_at"],
            },
            "resources": [],
        },
    )
    db.add(connection)
    db.flush()

    def ingest(resource, records):
        for offset in range(0, len(records), 200):
            _, errors = persist_page(
                db,
                connection,
                resource_for(resource),
                clean(records[offset : offset + 200]),
            )
            if errors:
                raise ValueError(
                    f"Invalid masked fixture records: {resource} ({errors})"
                )

    products = []
    for product in data["products"]:
        product = {
            **product,
            "codigoInterno": product.get("codigoSKU"),
            "produtoBase": {"id": product["produtoBaseId"]}
            if product.get("produtoBaseId")
            else None,
            "categorias": [
                {"nivel": key.removeprefix("categoria_").upper(), "nome": value}
                for key, value in product.items()
                if key.startswith("categoria_") and value
            ],
        }
        products.append(product)
    ingest("products", products)
    ingest("parties", data["customers"])
    ingest(
        "sellers",
        [{**seller, "ativo": seller["queue_eligible"]} for seller in data["sellers"]],
    )
    lines = defaultdict(list)
    for item in data["items"]:
        lines[item["idPedido"]].append({**item, "produto": {"id": item["idProduto"]}})
    orders = []
    for order in data["order_history"] + data["orders"]:
        orders.append(
            {
                **order,
                "cliente": {"id": order["idCliente"]},
                "representante": {"id": order["idRepresentante"]},
                "entidade": {"id": order["idEntidade"]},
                "itens": lines[order["id"]],
            }
        )
    ingest("sales_orders", orders)
    for resource in ("receivables", "payables"):
        ingest(
            resource,
            [
                {
                    **title,
                    "entidade": {"id": title["idEntidade"]},
                    "terceiro": {"id": title["idTerceiro"]},
                }
                for title in data[resource]
            ],
        )
    # The datasource already flattened each reported installment. Preserve its
    # actual dates/method/amount rather than inventing settlement rules from a card name.
    valid_titles = {title["id"] for title in data["receivables"]}
    for row in data["payment_schedules"]:
        if row["idContaReceber"] not in valid_titles:
            raise ValueError("Missing parent title in masked fixture")
        db.add(
            PaymentComponent(
                id=stable_id(key, "fixture-payment-component", row["id"]),
                tenant_id=tenant,
                store_id=store,
                connection_id=key,
                obligation_id=stable_id(key, "receivables", row["idContaReceber"]),
                component_key=str(row["id"]),
                kind="expected_card_receipt"
                if row["tipo"] == "cartao"
                else "settlement_component",
                method={
                    "cartao": "card",
                    "dinheiro": "cash",
                    "baixaContabil": "accounting_offset",
                    "adiantamentoRecebido": "advance",
                }.get(row["tipo"], row["tipo"]),
                gross=Decimal(str(row["valorBruto"])).quantize(Decimal("0.00000001"))
                if row["valorBruto"] is not None
                else None,
                net=Decimal(str(row["valorLiquido"])).quantize(Decimal("0.00000001"))
                if row["valorLiquido"] is not None
                else None,
                scheduled_on=parse_date(row["data"]),
                installment_number=row["parcela"],
                installment_count=row["numParcelas"],
                attributes={"provenance": "masked Grafana itempagamento"},
                references={},
            )
        )
    for row in data["bank_transactions"]:
        value = Decimal(str(row["valor"])).quantize(Decimal("0.00000001"))
        db.add(
            FinanceEntry(
                id=stable_id(key, "bank-transaction", row["id"]),
                tenant_id=tenant,
                store_id=store,
                entry_type="bank_transaction",
                direction="incoming" if value >= 0 else "outgoing",
                currency="BRL",
                amount=abs(value),
                business_date=datetime.fromisoformat(row["dataTransacao"]).date(),
                description=row.get("descricao")
                or row.get("titulo")
                or "Movimentação importada",
                status="posted",
                external_reference=str(row["id"]),
                attributes={"account_id": "grafana-observed-account", "fixture": True},
                updated_at=captured,
            )
        )
    for row in data["bank_history"]:
        value = Decimal(str(row["net"])).quantize(Decimal("0.00000001"))
        db.add(
            FinanceEntry(
                id=stable_id(key, "bank-daily-flow", row["day"]),
                tenant_id=tenant,
                store_id=store,
                entry_type="bank_daily_flow",
                direction="incoming" if value >= 0 else "outgoing",
                currency="BRL",
                amount=abs(value),
                business_date=parse_date(row["day"]),
                description="Movimentação líquida diária agregada da origem",
                status="posted",
                external_reference=row["day"],
                attributes={
                    "account_id": "grafana-observed-account",
                    "grain": "daily",
                    "fixture": True,
                },
                updated_at=captured,
            )
        )
    for resource in (
        "products",
        "parties",
        "sellers",
        "sales_orders",
        "receivables",
        "payables",
    ):
        stream = db.scalar(
            select(SyncStream).where(
                SyncStream.connection_id == key, SyncStream.resource == resource
            )
        )
        if stream is None:
            stream = SyncStream(
                tenant_id=tenant, store_id=store, connection_id=key, resource=resource
            )
            db.add(stream)
        stream.last_success_at = captured
        stream.next_poll_at = captured + timedelta(days=365)
        stream.status = "completed"
    active = next(
        (seller for seller in data["sellers"] if seller["queue_eligible"]), None
    )
    if active:
        db.add(
            Record(
                tenant_id=tenant,
                store_id=store,
                kind="erp_identity_link",
                source_id=f"{key}:sellers:{active['id']}",
                data={
                    "connection_id": key,
                    "resource": "sellers",
                    "external_id": str(active["id"]),
                    "subject": subject,
                },
            )
        )
    target = db.get(Store, store)
    defaults = json.loads((DIRECTORY / "store-settings.json").read_text())
    target.settings = {**target.settings, **defaults, "bi_primary_connection": key}
    from .fixture_evidence import seed_evidence

    if evidence:
        seed_evidence(db, connection, fixture)
    return key
