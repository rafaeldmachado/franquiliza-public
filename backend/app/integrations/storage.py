"""Atomic, batch-oriented ingestion. One page and its cursor commit together."""

import hashlib
from collections import defaultdict
from decimal import Decimal

import simplejson as json
from sqlalchemy import (
    cast,
    delete,
    select,
    update,
    values as sql_values,
    column,
    String,
)
from sqlalchemy.dialects.postgresql import JSONB, insert

from ..db import Record, now, uid
from ..erp_models import (
    Document,
    DocumentLine,
    InventoryBalance,
    Obligation,
    PaymentComponent,
    Settlement,
    SourceRecord,
    SourceRevision,
    SyncStream,
)
from .mapping import parse_datetime, stable_id, ident, payment_components
from .adapters import get_adapter
from .varejonline import external_key


def digest(payload):
    return hashlib.sha256(
        json.dumps(
            payload,
            sort_keys=True,
            use_decimal=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
    ).hexdigest()


def scope(connection):
    return dict(
        tenant_id=connection.tenant_id,
        store_id=connection.store_id,
        connection_id=connection.id,
    )


def upsert(db, model, values):
    if not values:
        return
    # Bound PostgreSQL bind parameter counts even for unusually large ERP pages.
    for start in range(0, len(values), 200):
        statement = insert(model).values(values[start : start + 200])
        db.execute(
            statement.on_conflict_do_update(
                index_elements=["id"],
                set_={
                    key: getattr(statement.excluded, key)
                    for key in values[0]
                    if key != "id"
                },
            )
        )


def project_records(db, connection, resource, mapped):
    """Compatibility views for the existing catalog/dashboard; never expose source data."""
    values = []
    for source_id, p, canonical in mapped:
        external_id = external_key(resource, p)
        if resource.name in ("products", "services"):
            data = {
                "name": canonical["name"],
                "category": " / ".join(
                    c.get("nome", "") for c in p.get("categorias") or []
                ),
                "price": p.get("preco"),
                "variants": [
                    str(v.get("valor", "")) for v in p.get("valorAtributos") or []
                ],
                "active": p.get("ativo"),
                "published": False,
                "description": "",
                "image": "",
            }
            # Preserve ERP media in canonical storage and the legacy flag for rollback.
            kind = "product"
        elif resource.name == "sales_orders":
            canceled = canonical["status"] == "canceled"
            day = canonical["business_date"]
            if day is None or canonical["total"] is None:
                continue
            data = {
                "date": day.isoformat(),
                "seller": ident(p.get("representante")) or "",
                "customer": canonical["party_external_id"] or "",
                "net": Decimal(0) if canceled else canonical["total"],
                "units": Decimal(0)
                if canceled
                else sum(
                    (
                        Decimal(str(line.get("quantidade", 0)))
                        for line in p.get("itens") or []
                    ),
                    Decimal(0),
                ),
                "basis": "sales_order",
                "canceled": canceled,
            }
            kind = "sale"
        else:
            continue
        values.append(
            dict(
                id=uid(),
                tenant_id=connection.tenant_id,
                store_id=connection.store_id,
                kind=kind,
                source_id=connection.id
                + ":"
                + ("services:" if resource.name == "services" else "")
                + external_id,
                data=data,
                updated_at=now(),
            )
        )
    if values:
        statement = insert(Record).values(values)
        incoming = cast(statement.excluded.data, JSONB)
        if resource.name in ("products", "services"):
            incoming = (
                incoming.op("-")("published").op("-")("description").op("-")("image")
            )
            incoming = cast(Record.data, JSONB).op("||")(incoming)
        db.execute(
            statement.on_conflict_do_update(
                index_elements=["tenant_id", "store_id", "kind", "source_id"],
                set_={"data": incoming, "updated_at": statement.excluded.updated_at},
            )
        )
    reconcile_returns(db, connection, resource, mapped)
    patches = []
    if resource.name == "inventory_current":
        patches = [
            (
                connection.id + ":" + data["product_external_id"],
                {"stock": data["available"], "stock_observed_at": now().isoformat()},
            )
            for _, _, data in mapped
        ]
    elif resource.name == "products" and mapped:
        product_ids = [external_key(resource, p) for _, p, _ in mapped]
        balances = db.scalars(
            select(InventoryBalance).where(
                InventoryBalance.connection_id == connection.id,
                InventoryBalance.balance_type == "operational_current",
                InventoryBalance.product_external_id.in_(product_ids),
            )
        )
        patches = [
            (
                connection.id + ":" + balance.product_external_id,
                {
                    "stock": balance.available,
                    "stock_observed_at": balance.updated_at.isoformat(),
                },
            )
            for balance in balances
        ]
    if patches:
        patch_rows = sql_values(
            column("source_id", String), column("patch", JSONB), name="stock_patch"
        ).data(patches)
        db.execute(
            update(Record)
            .where(
                Record.tenant_id == connection.tenant_id,
                Record.store_id == connection.store_id,
                Record.kind == "product",
                Record.source_id == patch_rows.c.source_id,
            )
            .values(
                data=cast(Record.data, JSONB).op("||")(patch_rows.c.patch),
                updated_at=now(),
            )
        )


def reconcile_returns(db, connection, resource, mapped):
    """Canceled return entries remain visible even when the returns API deletes them."""
    if resource.name not in ("sales_returns", "inbound_movements") or not mapped:
        return
    from sqlalchemy.orm import aliased

    return_doc = aliased(Document)
    inbound_doc = aliased(Document)
    query = (
        select(return_doc.id, inbound_doc.status)
        .select_from(return_doc)
        .join(
            SourceRecord,
            (
                SourceRecord.external_id
                == return_doc.references["inbound_movement"]["external_id"].astext
            )
            & (SourceRecord.connection_id == connection.id)
            & (SourceRecord.resource == "inbound_movements"),
        )
        .join(inbound_doc, inbound_doc.id == SourceRecord.id)
        .where(
            return_doc.connection_id == connection.id, return_doc.kind == "sales_return"
        )
    )
    ids = [record_id for record_id, _, _ in mapped]
    query = query.where(
        return_doc.id.in_(ids)
        if resource.name == "sales_returns"
        else inbound_doc.id.in_(ids)
    )
    matches = db.execute(query).all()
    if matches:
        updates = sql_values(
            column("id", String), column("status", String), name="return_status"
        ).data(
            [
                (record_id, "canceled" if status == "canceled" else "recorded")
                for record_id, status in matches
            ]
        )
        db.execute(
            update(Document)
            .where(Document.id == updates.c.id, Document.connection_id == connection.id)
            .values(status=updates.c.status, updated_at=now())
        )


def validate_row(model, data):
    from sqlalchemy import Boolean, Integer, String

    from .extensions import EXTENSIONS

    if "extensions" in data.get("attributes", {}):
        EXTENSIONS.validate_python(data["attributes"]["extensions"])
    for key, value in data.items():
        column = model.__table__.c[key]
        if value is None:
            if not column.nullable:
                raise ValueError("missing_canonical_field")
        elif isinstance(column.type, Boolean) and type(value) is not bool:
            raise ValueError("invalid_boolean")
        elif isinstance(column.type, Integer) and type(value) is not int:
            raise ValueError("invalid_integer")
        elif isinstance(column.type, String) and not isinstance(value, str):
            raise ValueError("invalid_string")
        elif key in (
            "attributes",
            "references",
            "composition",
            "variant_attributes",
        ) and not isinstance(value, dict):
            raise ValueError("invalid_object")
        elif key in ("roles", "classifications") and not isinstance(value, list):
            raise ValueError("invalid_roles")


def persist_page(db, connection, resource, payload, *, force=False):
    adapter = get_adapter(connection.provider)
    scoped = scope(connection)
    observed = now()
    records = {}
    for item in payload:
        # A missing branch stops the page; records for other branches are discarded
        # before source persistence, including when the upstream filter is ignored.
        if not adapter.in_scope(resource, item, connection.branch_id):
            continue
        payload_hash = digest(item)
        try:
            external_id = adapter.external_key(resource, item)
            mapping_error = None
        except (KeyError, TypeError, ValueError):
            external_id = "quarantine:" + payload_hash
            mapping_error = "invalid_identity"
        record_id = stable_id(connection.id, resource.name, external_id)
        try:
            updated = parse_datetime(
                item.get("dataAlteracao") or item.get("dataAlteração")
            )
        except (ValueError, TypeError):
            updated = None
        records[record_id] = dict(
            id=record_id,
            **scoped,
            resource=resource.name,
            external_id=external_id,
            payload=item,
            payload_hash=payload_hash,
            source_updated_at=updated,
            observed_at=observed,
            schema_version=1,
            mapping_version=adapter.mapping_version,
            mapping_error=mapping_error,
        )
    if not records:
        return 0, 0
    previous = {
        r.id: r
        for r in db.scalars(select(SourceRecord).where(SourceRecord.id.in_(records)))
    }
    revisions = []
    changed = []
    canonical = defaultdict(list)
    children = defaultdict(list)
    components = {}
    projections = []
    quarantined = 0
    visibility_changed = False
    for record_id, value in records.items():
        old = previous.get(record_id)
        revisions.append(
            dict(
                id=stable_id(record_id, "revision", value["payload_hash"]),
                **scoped,
                source_id=record_id,
                payload_hash=value["payload_hash"],
                payload=value["payload"],
                observed_at=observed,
            )
        )
        if (
            old
            and old.source_updated_at
            and value["source_updated_at"]
            and old.source_updated_at > value["source_updated_at"]
        ):
            continue  # archive late evidence without overwriting newer canonical state
        if (
            old
            and old.payload_hash == value["payload_hash"]
            and old.mapping_version == adapter.mapping_version
            and not force
        ):
            # Mapping errors remain visible until a deliberate replay or changed data.
            value["mapping_error"] = old.mapping_error
            changed.append(value)
            quarantined += int(bool(value["mapping_error"]))
            continue
        if not value["mapping_error"]:
            try:
                model, data, lines = adapter.map_record(resource, value["payload"])
                if model:
                    validate_row(model, data)
                    child_model = (
                        DocumentLine
                        if model is Document
                        else Settlement
                        if model is Obligation
                        else None
                    )
                    if child_model:
                        for line in lines:
                            validate_row(child_model, line)
                    if model is Obligation:
                        components[record_id] = payment_components(value["payload"])
                        for component in components[record_id]:
                            validate_row(PaymentComponent, component)
                    canonical[model].append(
                        dict(id=record_id, **scoped, **data, updated_at=observed)
                    )
                    children[model].append((record_id, lines))
                    projections.append((record_id, value["payload"], data))
            except Exception:  # source evidence must survive mapper/schema drift
                value["mapping_error"] = "invalid_canonical_payload"
        if value["mapping_error"]:
            quarantined += 1
        if old and bool(old.mapping_error) != bool(value["mapping_error"]):
            visibility_changed = True
        changed.append(value)
    upsert(db, SourceRecord, changed)
    # Late/stale revisions still reference the existing source record.
    for start in range(0, len(revisions), 200):
        db.execute(
            insert(SourceRevision)
            .values(revisions[start : start + 200])
            .on_conflict_do_nothing()
        )
    for model, values in canonical.items():
        upsert(db, model, values)
        if model is Document:
            ids = [record_id for record_id, _ in children[model]]
            db.execute(delete(DocumentLine).where(DocumentLine.document_id.in_(ids)))
            lines = [
                dict(
                    id=stable_id(record_id, "line", line["line_key"]),
                    document_id=record_id,
                    **scoped,
                    **line,
                )
                for record_id, items in children[model]
                for line in items
            ]
            upsert(db, DocumentLine, lines)
        elif model is Obligation:
            ids = [record_id for record_id, _ in children[model]]
            db.execute(delete(Settlement).where(Settlement.obligation_id.in_(ids)))
            lines = [
                dict(
                    id=stable_id(record_id, "settlement", "aggregate"),
                    obligation_id=record_id,
                    **scoped,
                    **line,
                )
                for record_id, items in children[model]
                for line in items
            ]
            upsert(db, Settlement, lines)
            db.execute(
                delete(PaymentComponent).where(PaymentComponent.obligation_id.in_(ids))
            )
            component_rows = [
                dict(
                    id=stable_id(record_id, "component", component["component_key"]),
                    obligation_id=record_id,
                    **scoped,
                    **component,
                )
                for record_id in ids
                for component in components.get(record_id, [])
            ]
            upsert(db, PaymentComponent, component_rows)
    adapter.project(db, connection, resource, projections)
    if resource.name == "products" and projections:
        from ..storefront_presentation import remember_catalog_fields

        remember_catalog_fields(db, connection, projections)
    if resource.name in ("products", "inventory_current") and (
        projections or visibility_changed
    ):
        from ..storefront_index import queue_catalog_refresh

        queue_catalog_refresh(db, connection.tenant_id, connection.store_id)
        if resource.name == "products":
            from .datasets import product_recipients

            for recipient in product_recipients(db, connection.id):
                queue_catalog_refresh(db, recipient.tenant_id, recipient.store_id)
    discover(db, connection, resource, changed)
    return len(records), quarantined


def discover(db, connection, resource, records):
    names = get_adapter(connection.provider).child_resources(
        connection, resource, records
    )
    for name in set(names):
        statement = insert(SyncStream).values(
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
        # Existing child streams retain their checkpoints. Changed fiscal documents
        # can wake previously unavailable XMLs without continuously polling all XMLs.
        statement = statement.on_conflict_do_nothing(
            index_elements=["connection_id", "resource"]
        )
        db.execute(statement)
