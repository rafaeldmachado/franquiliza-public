"""Store/connection-scoped evidence for purchase planning, with no customer payloads."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import text

from ..bi.api import sources
from ..db import Store
from .inputs import month
from .taxonomy import Grade, UNKNOWN, product, unit

ZERO = Decimal(0)
MAX_LINES = 250_000

DOCUMENTS = """
    FROM erp_documents d JOIN erp_source_records src
      ON src.id = d.id AND src.mapping_error IS NULL
    WHERE d.tenant_id = :tenant AND d.store_id = :store AND d.connection_id = :connection
      AND (d.location_external_id = :branch OR d.location_external_id IS NULL)
      AND d.kind = :kind AND d.status <> 'canceled' AND d.currency = 'BRL'
"""
STOCK = """
    FROM erp_inventory_balances b
    JOIN erp_source_records s ON s.id = b.id AND s.mapping_error IS NULL
    WHERE b.tenant_id = :tenant AND b.store_id = :store AND b.connection_id = :connection
      AND b.location_external_id = :branch
      AND b.balance_type IN ('operational_current', 'physical_history')
"""
STOCK_DAY = "coalesce(b.as_of, timezone(:timezone, s.observed_at)::date)"


@dataclass(frozen=True)
class Sale:
    order: str
    day: date
    customer: str | None
    product: str
    grade: Grade
    pieces: Decimal
    gross: Decimal | None
    net: Decimal | None


@dataclass(frozen=True)
class Balance:
    product: str
    available: Decimal
    reservation_known: bool


@dataclass
class Evidence:
    products: dict
    sales: list[Sale]
    first_purchases: dict
    balances: list[Balance]
    history_start: date | None
    history_through: date | None
    stock_date: date | None
    returned_units: Decimal = ZERO
    unlinked_returns: int = 0


def source_context(db, access, connection):
    store = db.get(Store, access.store_id)
    zone = ZoneInfo(store.timezone)
    clock = datetime.now(zone).date()
    fixture = connection.config.get("fixture")
    if fixture:
        clock = date.fromisoformat(fixture["end"]) + timedelta(days=1)
    params = {
        "tenant": access.tenant_id,
        "store": access.store_id,
        "connection": connection.id,
        "branch": connection.branch_id,
        "timezone": store.timezone,
    }
    start, last = db.execute(
        text("SELECT min(business_date), max(business_date)" + DOCUMENTS),
        {**params, "kind": "sales_order"},
    ).one()
    sales_sync = db.execute(
        text("""SELECT last_success_at FROM erp_sync_streams
                WHERE tenant_id=:tenant AND store_id=:store AND connection_id=:connection
                AND resource='sales_orders'"""),
        params,
    ).scalar_one_or_none()
    through = (
        min(sales_sync.astimezone(zone).date(), clock) - timedelta(days=1)
        if sales_sync
        else last
    )
    if fixture:
        through = date.fromisoformat(fixture["end"])
    return params, clock, start, through


def available_sources(db, access):
    result = []
    for connection in sources(db, access):
        params, clock, start, through = source_context(db, access, connection)
        stock = db.execute(
            text("SELECT max(" + STOCK_DAY + ")" + STOCK), params
        ).scalar()
        result.append(
            {
                "id": connection.id,
                "label": connection.config.get("source", {}).get("branch_name")
                or f"Filial {connection.branch_id}",
                "as_of": max(clock, stock) if stock else clock,
                "stock": stock,
                "history_start": start,
                "history_through": through,
            }
        )
    return result


def load_products(db, params, policy):
    rows = db.execute(
        text("""
        SELECT s.external_id, p.sku, p.name, p.reference, p.parent_external_id, p.unit,
            p.classifications, p.variant_attributes, p.active, p.saleable, p.is_parent,
            p.attributes
        FROM erp_visible_products p JOIN erp_product_sources s
          ON s.id=p.id AND s.resource='products' AND s.mapping_error IS NULL
        WHERE p.tenant_id=:tenant AND p.store_id=:store AND p.connection_id=:connection
        ORDER BY s.external_id
    """),
        params,
    ).all()
    products = {row.external_id: product(row, policy) for row in rows}
    for row in rows:
        item = products[row.external_id]
        if row.parent_external_id and (not row.reference or row.reference == row.sku):
            parent = products.get(row.parent_external_id)
            model = (
                parent.model
                if parent and parent.model
                else f"Base {row.parent_external_id}"
            )
            products[row.external_id] = replace(item, model=model)
    return products


def order_rows(db, params):
    # Resolve anonymous placeholders server-side. Identity is scoped to one connection.
    # The min purchase considers all available history before the as-of date.
    return db.execute(text(_ORDER_SQL), params).all()


_ORDER_SQL = """
    WITH orders AS MATERIALIZED (
      SELECT d.id, d.business_date AS day, d.total, src.external_id,
        CASE WHEN d.party_external_id NOT IN ('','0')
          AND upper(trim(coalesce(p.name, d.attributes->>'party_name', '')))
              NOT IN ('', 'DIVERSOS')
          THEN d.party_external_id END AS customer
      FROM erp_documents d JOIN erp_source_records src
        ON src.id = d.id AND src.mapping_error IS NULL
      LEFT JOIN LATERAL (
        SELECT name FROM erp_visible_parties
        WHERE connection_id=d.connection_id AND external_id=d.party_external_id
        AND resource='parties' LIMIT 1
      ) p ON true
      WHERE d.tenant_id=:tenant AND d.store_id=:store AND d.connection_id=:connection
        AND (d.location_external_id=:branch OR d.location_external_id IS NULL)
        AND d.kind='sales_order' AND d.status <> 'canceled' AND d.currency='BRL'
        AND d.business_date <= :as_of
    ), firsts AS (
      SELECT customer, min(day) AS first FROM orders
      WHERE customer IS NOT NULL GROUP BY customer
    )
    SELECT o.id, o.day, o.total, o.customer, f.first, o.external_id,
        l.product_external_id, l.unit, l.quantity, l.total AS line_total,
        coalesce(l.discount, 0) AS discount
    FROM orders o JOIN erp_document_lines l ON l.document_id = o.id
    LEFT JOIN firsts f USING (customer)
    WHERE o.day >= :earliest AND l.quantity > 0 AND l.attributes->>'source_bucket' = 'itens'
    ORDER BY o.id, l.id
    LIMIT :maximum
"""


def sales_evidence(db, params, products, policy):
    rows = order_rows(db, params)
    if len(rows) == params["maximum"]:
        raise HTTPException(
            422, "O histórico excede o limite de linhas para esta simulação."
        )
    returned = db.execute(
        text(
            """
        SELECT d.references->'sales_order'->>'external_id' AS original,
            l.product_external_id, l.unit, sum(abs(l.quantity)) AS units, count(*) AS lines
    """
            + DOCUMENTS.replace(
                "    WHERE", "    JOIN erp_document_lines l ON l.document_id=d.id WHERE"
            )
            + """
        AND d.business_date <= :as_of
        AND d.business_date >= :earliest AND l.quantity <> 0
        GROUP BY 1, 2, 3
    """
        ),
        {**params, "kind": "sales_return"},
    ).all()
    refunds = Counter()
    return_lines = Counter()
    unlinked = 0
    for row in returned:
        if row.original is None or not row.product_external_id:
            unlinked += row.lines
            continue
        item = products.get(row.product_external_id)
        key = (
            row.original,
            row.product_external_id,
            unit(row.unit or (item.grade.unit if item else None)),
        )
        refunds[key] += row.units
        return_lines[key] += row.lines

    order_lines = defaultdict(list)
    first_purchases = {}
    for row in rows:
        order_lines[row.id].append(row)
        if row.customer:
            first_purchases[row.customer] = row.first

    sales = []
    returned_units = ZERO
    for lines in order_lines.values():
        # Keep the established commercial order net and allocate it once using the
        # discounted line weights. Quantity weights keep unpriced lines usable.
        weights = [
            max(ZERO, (row.line_total or ZERO) - max(ZERO, row.discount))
            for row in lines
        ]
        if not sum(weights):
            weights = [row.quantity for row in lines]
        denominator = sum(weights)
        for row, weight in zip(lines, weights, strict=True):
            item = products.get(row.product_external_id)
            grade = item.grade if item else Grade((UNKNOWN,) * len(policy.grade_fields), UNKNOWN, False)
            grade = replace(grade, unit=unit(row.unit) if row.unit else grade.unit)
            refund_key = (row.external_id, row.product_external_id, grade.unit)
            refund = min(row.quantity, refunds[refund_key])
            refunds[refund_key] -= refund
            returned_units += refund
            units = row.quantity - refund
            if units <= 0:
                continue
            if row.total is None or row.total < 0:
                gross = net = None
            else:
                net = row.total * weight / denominator
                gross = net + max(ZERO, row.discount)
                gross *= units / row.quantity
                net *= units / row.quantity
            sales.append(
                Sale(
                    row.id,
                    row.day,
                    row.customer,
                    row.product_external_id or "",
                    grade,
                    units,
                    gross,
                    net,
                )
            )
    unlinked += sum(return_lines[key] for key, units in refunds.items() if units)
    return sales, first_purchases, returned_units, unlinked


def load_evidence(db, access, context):
    connection = next(
        (c for c in sources(db, access) if c.id == context.connection), None
    )
    if connection is None:
        raise HTTPException(404, "Origem indisponível para a loja.")
    params, clock, start, through = source_context(db, access, connection)
    latest_stock = db.execute(
        text("SELECT max(" + STOCK_DAY + ")" + STOCK), params
    ).scalar()
    if context.as_of > max(clock, latest_stock or clock):
        raise HTTPException(422, "A data-base ultrapassa o relógio da origem.")
    params.update(
        as_of=context.as_of,
        earliest=month(context.comparable_from, -36),
        maximum=MAX_LINES + 1,
    )
    products = load_products(db, params, context.taxonomy)
    sales, firsts, returns, unlinked = sales_evidence(db, params, products, context.taxonomy)
    stock = db.execute(
        text(
            """
        SELECT DISTINCT ON (b.product_external_id) b.product_external_id,
            b.available, b.on_hand, b.reserved
    """
            + STOCK
            + " AND "
            + STOCK_DAY
            + """ = :as_of
        ORDER BY b.product_external_id, (b.balance_type='operational_current') DESC,
            s.observed_at DESC, b.id
    """
        ),
        params,
    ).all()
    balances = [
        Balance(
            row.product_external_id,
            max(
                ZERO,
                row.available
                if row.available is not None
                else (row.on_hand or ZERO) - (row.reserved or ZERO),
            ),
            row.available is not None or row.reserved is not None,
        )
        for row in stock
        if row.available is not None or row.on_hand is not None
    ]
    return Evidence(
        products,
        sales,
        firsts,
        balances,
        start,
        through,
        context.as_of if stock else None,
        returns,
        unlinked,
    )
