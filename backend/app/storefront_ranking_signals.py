"""Read pi-server ranking evidence from the store's canonical ERP facts."""

import math
import re
from collections import defaultdict
from datetime import timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, select

from .db import Connection
from .erp_models import Document, DocumentLine, InventoryBalance, SourceRecord
from .storefront_merchandising import rank_products


def _document_lines(store, connections):
    return (
        select(
            Document.connection_id,
            Document.kind,
            Document.occurred_at,
            Document.operation,
            SourceRecord.external_id.label("document"),
            func.coalesce(
                DocumentLine.references["sales_order"]["external_id"].as_string(),
                Document.references["sales_order"]["external_id"].as_string(),
            ).label("order"),
            DocumentLine.product_external_id.label("product"),
            DocumentLine.quantity,
        )
        .select_from(Document)
        .join(Connection, Connection.id == Document.connection_id)
        .join(SourceRecord, SourceRecord.id == Document.id)
        .join(
            DocumentLine,
            and_(
                DocumentLine.document_id == Document.id,
                DocumentLine.connection_id == Document.connection_id,
            ),
        )
        .where(
            Document.tenant_id == store.tenant_id,
            Document.store_id == store.id,
            Document.connection_id.in_(connections),
            Document.location_external_id == Connection.branch_id,
            SourceRecord.mapping_error.is_(None),
        )
    )


def _net_sales(db, documents, clock, products):
    cutoff = clock - timedelta(days=90)
    recent = clock - timedelta(days=30)
    orders = documents.where(
        Document.kind == "sales_order",
        Document.status != "canceled",
        Document.business_date.between(
            cutoff.date() - timedelta(days=1), clock.date() + timedelta(days=1)
        ),
        Document.occurred_at.between(cutoff, clock),
        DocumentLine.attributes["source_bucket"].as_string() == "itens",
    ).cte("ranking_orders")
    order_dates = (
        select(orders.c.connection_id, orders.c.document, orders.c.occurred_at)
        .distinct()
        .subquery()
    )
    # Prefer the order's linked, uncanceled shipments as a whole. A shipment
    # with no identifiable order cannot establish a retail sale on its own.
    outbound_lines = documents.where(
        Document.kind == "outbound_movement",
        Document.status != "canceled",
        Document.occurred_at <= clock,
        DocumentLine.attributes["source_bucket"].as_string() == "mercadorias",
    ).subquery()
    outbound = (
        select(
            outbound_lines.c.connection_id,
            outbound_lines.c.order,
            outbound_lines.c.product,
            outbound_lines.c.quantity,
            order_dates.c.occurred_at,
        )
        .join(
            order_dates,
            and_(
                order_dates.c.connection_id == outbound_lines.c.connection_id,
                order_dates.c.document == outbound_lines.c.order,
            ),
        )
        .cte("ranking_shipments")
    )
    shipped = (
        select(1)
        .where(
            outbound.c.connection_id == orders.c.connection_id,
            outbound.c.order == orders.c.document,
        )
        .exists()
    )
    sales = (
        select(
            orders.c.connection_id,
            orders.c.product,
            orders.c.quantity,
            orders.c.occurred_at,
        )
        .where(~shipped)
        .union_all(
            select(
                outbound.c.connection_id,
                outbound.c.product,
                outbound.c.quantity,
                outbound.c.occurred_at,
            )
        )
        .subquery()
    )
    net = defaultdict(lambda: [0, 0])
    for connection, product, total, last30 in db.execute(
        select(
            sales.c.connection_id,
            sales.c.product,
            func.sum(sales.c.quantity),
            func.sum(sales.c.quantity).filter(sales.c.occurred_at >= recent),
        ).group_by(sales.c.connection_id, sales.c.product)
    ):
        if key := products.get((connection, product)):
            net[key][0] += float(total or 0)
            net[key][1] += float(last30 or 0)
    return net


def sold_by_product(db, store, clock, rows):
    products = {(row.connection_id, row.external_id): (row.connection_id, row.external_id) for row in rows}
    if not products:
        return {}
    documents = _document_lines(store, {connection for connection, _ in products})
    net = _net_sales(db, documents, clock, products)
    operation = func.upper(Document.operation)
    _receipts(
        db, documents.where(operation.contains("DEVOL"), operation.contains("VENDA")),
        clock, products, {}, net, use_age=False,
    )
    return {key: max(0, count[0]) for key, count in net.items()}


def _receipts(db, documents, clock, products, remaining, net, *, use_age):
    if not use_age:
        documents = documents.where(Document.occurred_at >= clock - timedelta(days=90))
    age = defaultdict(lambda: [0, 0, 0])
    for row in db.execute(
        documents.where(
            Document.kind == "inbound_movement",
            Document.status != "canceled",
            Document.occurred_at <= clock,
            DocumentLine.quantity > 0,
            DocumentLine.attributes["source_bucket"].as_string() == "itensDisponiveis",
        )
        .order_by(Document.occurred_at.desc())
        .execution_options(yield_per=1000)
    ):
        sku = row.connection_id, row.product
        key = products.get(sku)
        if not key:
            continue
        units = float(row.quantity)
        days = (clock - row.occurred_at).total_seconds() / 86400
        operation = (row.operation or "").upper()
        if (
            net is not None
            and "DEVOL" in operation
            and "VENDA" in operation
            and days <= 90
        ):
            net[key][0] -= units
            if days <= 30:
                net[key][1] -= units
        if use_age and remaining[sku] > 0:
            take = min(remaining[sku], units)
            age[key][0] += take * days
            age[key][1] += take
            age[key][2] += take
            remaining[sku] -= take
    return age


def _exposure(db, store, connections, clock, products):
    days = defaultdict(dict)
    balance = InventoryBalance
    for connection, product, day, on_hand in db.execute(
        select(
            balance.connection_id,
            balance.product_external_id,
            balance.as_of,
            balance.on_hand,
        )
        .join(Connection, Connection.id == balance.connection_id)
        .join(SourceRecord, SourceRecord.id == balance.id)
        .where(
            balance.tenant_id == store.tenant_id,
            balance.store_id == store.id,
            balance.connection_id.in_(connections),
            balance.location_external_id == Connection.branch_id,
            balance.balance_type == "physical_history",
            balance.as_of.between((clock - timedelta(days=90)).date(), clock.date()),
            balance.on_hand.is_not(None),
            SourceRecord.mapping_error.is_(None),
        )
        .execution_options(yield_per=1000)
    ):
        if key := products.get((connection, product)):
            days[key][day] = days[key].get(day, False) or on_hand > 0
    return days


def ranking_signals(
    variants, clock, *, db=None, store=None, use_age=True, use_demand=True
):
    groups = defaultdict(list)
    for variant in variants:
        groups[variant["ranking_key"]].append(variant)
    age, net, days = {}, {}, {}
    remaining = {}
    if db is not None and variants and (use_age or use_demand):
        products = {
            variant["external_key"]: variant["ranking_key"] for variant in variants
        }
        remaining = {variant["external_key"]: variant["stock"] for variant in variants}
        connections = {key[0] for key in products}
        documents = _document_lines(store, connections)
        if use_demand:
            net = _net_sales(db, documents, clock, products)
            days = _exposure(db, store, connections, clock, products)
        age = _receipts(
            db,
            documents,
            clock,
            products,
            remaining,
            net if use_demand else None,
            use_age=use_age,
        )

    peers = defaultdict(list)
    signals = {}
    for key, items in groups.items():
        stock = sum(item["stock"] for item in items)
        age_weight, age_units, receipt_units = age.get(key, (0, 0, 0))
        for item in items:
            if created := item["created_at"]:
                units = remaining.get(item.get("external_key"), item["stock"])
                age_weight += units * max(0, (clock - created).total_seconds() / 86400)
                age_units += units
        sales90, sales30 = net.get(key, (0, 0))
        observed = days.get(key, {})
        exposure = (
            90 * max(0.15, sum(observed.values()) / len(observed))
            if len(observed) >= 14
            else 90
        )
        rate = 0.6 * max(0, sales30) / 30 * 7 + 0.4 * max(0, sales90) / exposure * 7
        item = items[0]
        category = item.get("category") or "Outros"
        collection = item.get("collection") or ""
        peer = (
            category,
            item.get("gender"),
            re.sub(r"\d+", "", collection).upper(),
            int(math.log2(max(25, item.get("base_price") or 0) / 25)),
        )
        peers[peer].append(rate)
        signals[key] = {
            "ageDays": round(age_weight / age_units, 1) if age_units else None,
            "ageSource": "receipts"
            if stock and receipt_units >= stock
            else "estimated",
            "receiptCoverage": round(receipt_units / stock, 3) if stock else 0,
            "family": category,
            "collection": collection,
            "sales90": max(0, sales90),
            "ownRate": rate,
            "peer": peer,
        }
    peer_rates = {key: sum(rates) / len(rates) for key, rates in peers.items()}
    for signal in signals.values():
        peer_rate = peer_rates[signal["peer"]]
        sales = signal["sales90"]
        confidence = sales / (sales + 10)
        signal["weeklyDemand"] = round(
            confidence * signal["ownRate"] + (1 - confidence) * peer_rate, 4
        )
        signal["peerDemand"] = round(peer_rate, 4)
    return signals


def catalog_ranks(variants, score, clock, store, *, db=None):
    timezone = ZoneInfo(store.timezone)
    seed = f"{store.id}|{clock.astimezone(timezone).date()}"
    signals = ranking_signals(
        variants,
        clock,
        db=db,
        store=store,
        use_age=bool(score.weights["age"]),
        use_demand=bool(score.weights["demand"] or score.weights["excess"]),
    )
    return {
        id_: rank
        for rank, group in enumerate(
            rank_products(variants, score, signals, seed, clock, timezone)
        )
        for id_ in group["ids"]
    }
