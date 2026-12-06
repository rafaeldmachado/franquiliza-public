"""Supplement the original Grafana fixture with independently extracted bank/stock evidence."""

import gzip
import json
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from ..bank_models import BankAccount
from ..db import Store
from ..banking import allocate_account, import_statement
from ..erp_models import InventoryAggregate, SourceRecord
from ..integrations.storage import upsert, digest, persist_page
from ..integrations.mapping import stable_id
from ..integrations.varejonline import resource_for

DIRECTORY = Path(__file__).resolve().parents[2] / "fixtures" / "grafana"
VERSION = 2


def read_evidence(kind):
    with gzip.open(DIRECTORY / f"{kind}-masked.json.gz", "rt") as source:
        return json.load(source, parse_float=Decimal)


def seed_evidence(db, connection, original):
    from .fixtures import clean

    key, tenant, store = connection.id, connection.tenant_id, connection.store_id
    if connection.config.get("fixture", {}).get("evidence_version") == VERSION:
        return
    bank, inventory = read_evidence("bank"), read_evidence("inventory")
    # Each isolated fixture store represents an independent copy of the masked reference shop.
    account = stable_id(tenant, "fixture-bank-account", store)
    upsert(
        db,
        BankAccount,
        [
            dict(
                id=account,
                tenant_id=tenant,
                provider="banco_inter",
                external_reference=None,
                label="Conta bancária 01",
                currency="BRL",
                account_type="deposit",
                attributes={
                    "fixture": True,
                    "timezone": "America/Sao_Paulo",
                    "legacy_account_ids": ["grafana-observed-account"],
                    "history_basis": "owner_declared_whole_history",
                },
            )
        ],
    )
    allocate_account(db, tenant, store, account, 1)
    import_statement(db, tenant, account, clean(bank))

    def ingest(resource, records):
        for start in range(0, len(records), 200):
            _, errors = persist_page(
                db,
                connection,
                resource_for(resource),
                clean(records[start : start + 200]),
            )
            if errors:
                raise ValueError(f"Invalid {resource} evidence: {errors}")

    # Preserve the original masked descriptions/classifications while observing real costs/units.
    previous = {row["id"]: row for row in original["resources"]["products"]}
    products = []
    for row in inventory["products"]:
        old = previous.get(row["id"], {})
        products.append(
            {
                **old,
                "id": row["id"],
                "descricao": old.get("descricao") or f"Produto {row['id']}",
                "custoReferencial": row["reference_cost"],
                "unidade": row["unit"],
                "estoqueMinimo": row["minimum"],
                "estoqueMaximo": row["maximum"],
                "codigoInterno": old.get("codigoSKU"),
                "categorias": [
                    {"nivel": k.removeprefix("categoria_").upper(), "nome": v}
                    for k, v in old.items()
                    if k.startswith("categoria_") and v
                ],
                "produtoBase": {"id": old["produtoBaseId"]}
                if old.get("produtoBaseId")
                else None,
            }
        )
    ingest("products", products)
    ingest(
        "inventory_history",
        [
            dict(
                id=f"stock:{row['product_id']}:{row['observed_at']}",
                produto={"id": row["product_id"]},
                entidade={"id": 1},
                data=row["observed_at"][:10],
                quantidade=row["quantity"],
            )
            for row in inventory["stock"]
            if row["product_id"]
        ],
    )
    # Reported current SKU snapshots and historical group MAX statistics are distinct facts.
    records, values = [], []
    captured = datetime.fromisoformat(inventory["captured_at"])
    for row in inventory["history"]:
        grain = digest({"reference": row["reference"], "variant": row["variant"]})
        id = stable_id(key, "inventory_daily_max", grain + ":" + row["day"])
        records.append(
            dict(
                id=id,
                tenant_id=tenant,
                store_id=store,
                connection_id=key,
                resource="inventory_daily_max",
                external_id=grain + ":" + row["day"],
                payload=clean(row),
                payload_hash=digest(row),
                source_updated_at=None,
                observed_at=captured,
                schema_version=1,
                mapping_version=1,
                mapping_error=None,
            )
        )
        values.append(
            dict(
                id=id,
                tenant_id=tenant,
                store_id=store,
                connection_id=key,
                grain_key=grain,
                location_external_id="1",
                dimensions={
                    "offering_reference": row["reference"],
                    "variant_attributes": {"COR": row["variant"]},
                },
                as_of=datetime.fromisoformat(row["day"]).date(),
                statistic="daily_max",
                quantity_kind="positive_physical",
                quantity=row["quantity"],
                unit=None,
                attributes={"source": "storefront_inventory_day"},
                references={},
                updated_at=captured,
            )
        )
    upsert(db, SourceRecord, records)
    upsert(db, InventoryAggregate, values)
    aliases = inventory.get("normalization", {}).get("unit_aliases", {})
    for kind, source in [
        ("inbound_movements", inventory["receipts"]),
        ("outbound_movements", inventory["outbound"]),
    ]:
        grouped = defaultdict(list)
        for row in source:
            grouped[row["id"]].append(row)
        documents = []
        for id, lines in grouped.items():
            first = lines[0]
            documents.append(
                dict(
                    id=id,
                    data=first["data"],
                    cancelado=first["cancelado"],
                    entidade={"id": 1},
                    pedido={"id": first.get("idPedido")}
                    if first.get("idPedido")
                    else None,
                    operacao={"id": first.get("idOperacao")},
                    itens=[
                        dict(
                            id=line["line_id"],
                            produto={"id": line["product_id"]},
                            quantidade=line["quantity"],
                            unidade=aliases.get(line["unit"], line["unit"]),
                            unidadeOriginal=line["unit"],
                            valorTotal=line.get("amount"),
                        )
                        for line in lines
                    ],
                )
            )
        for document in documents:
            lines = document.pop("itens")
            if kind == "outbound_movements":
                document["mercadorias"] = lines
            else:
                # Current source export records the original bucket; keep non-stock/service buckets distinct.
                for line, raw in zip(lines, grouped[document["id"]]):
                    source_bucket = {
                        "disponivel": "itensDisponiveis",
                        "indisponivel": "itensIndisponiveis",
                        "nao_estocavel": "itensNaoEstocaveis",
                    }.get(raw.get("bucket"))
                    if source_bucket is None:
                        raise ValueError("Unknown receipt stock bucket")
                    document.setdefault(source_bucket, []).append(line)
        ingest(kind, documents)
    target = db.get(Store, store)
    target.settings = {
        **target.settings,
        "inventory_health_policy": {
            **target.settings.get("inventory_health_policy", {}),
            "unit_aliases": aliases,
        },
    }
    connection.config = {
        **connection.config,
        "fixture": {
            **connection.config.get("fixture", {}),
            "evidence_version": VERSION,
            "bank_as_of": bank["coverage"]["through"],
            "inventory_observed_at": inventory["stock"][0]["observed_at"],
        },
    }
